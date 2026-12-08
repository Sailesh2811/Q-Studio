# Dead-control matrix (Phase 2.5 M9)

Every control a person can reach on the production build, clicked, with what it did. A control **passes** when
it does something a person can observe: the address changes; a dialog, menu, window or file picker opens; the
page's accessibility tree changes (a state, a panel, a message); a canvas redraws; the page scrolls to or focuses
another part; a file is downloaded or text copied; or a request that changes something is sent. A disabled
control passes when it says why (a title, an `aria-describedby`, or a tooltip). It **fails** when it does none of
these ("dead"), is disabled without a reason, or has no accessible name.

- Spec: `frontend/e2e-prod/dead-controls.spec.ts` (crawler: `e2e-prod/crawl.ts`; screens: `e2e-prod/screens.ts`).
  It takes 15-20 minutes, so it has its own CI workflow (`.github/workflows/dead-controls.yml`: manual dispatch;
  a nightly schedule is written there, disabled) instead of CI's e2e job, and runs locally with
  `npm run test:dead-controls` (in `frontend/`) or `scripts/release_check.sh --dead-controls`. It fails on any
  failing row.
- Stack: `vite build` + `vite preview` (the production bundle, with its CSP) against a local API with
  `QSTUDIO_ENV=staging` and dev sign-in (production refuses dev sign-in and SQLite), the production feature
  profile (`QSTUDIO_PLATFORM_CONFIG=config/platform.production.yaml`, `QSTUDIO_SANDBOX=off`, batteries metered:
  `QSTUDIO_E2E_PROFILE=production`) and no model key (Aiden "not configured").
- One account, one project with the Grover Search template and one run. Before each click the screen is restored
  (Escape, or set up again from a fresh page load). Menus and dialogs a click opens are walked one level deep.
- Table: `node scripts/dead_controls_report.mjs test-results/dead-controls`.

## Exclusions (not clicked, on purpose)

| What | Why |
|---|---|
| Names starting Delete, Remove, Revoke, Discard, Erase, Purge, Empty, Move to trash, Reset; "… forever/permanently" | Destructive. Deleting a project or workflow and the Trash are covered by `run-options.spec.ts` ("a deleted project comes back from the Trash") |
| Sign out | Ends the session under test |
| Close project | Leaves the screen under test (covered by `a11y.spec.ts` "welcome and create project") |
| "Close &lt;tab&gt;" on the editor and page screens | Closes the tab under test; the chrome screen clicks it |
| Welcome: "Open &lt;example&gt; in a new project" (6) | Each creates a project; the same path is "Create project" plus "From a template…", which the matrix and `a11y.spec.ts` run |
| External links and links that open a new tab | Their address is checked, not followed (Documentation → `/docs/`, React Flow attribution) |
| The 3rd and later copies of a control repeated down a list (each run's Results, each cell's Run) | The first two are clicked; the rest are the same component ("repeat") |

## Result

Measured on 2026-11-10 (Chromium 145, the production build, the production feature profile). 19 screens,
**755 controls**: every one passed or is accounted for below. The Code view and the chat screen are from a
re-run after the last fixes (the list sampling and the reduced-motion allowance); every other screen is from the
full run just before it, on the same build.

Outcome columns: *state* = the accessibility tree, a canvas, the scroll position or the focus changed; *current* =
already the selected option (clicking it again is a no-op by design); *repeat* = not clicked because it is the
same control as one that was (the 3rd and later rows of a list; the 7th and later of a list of more than 24 in a
menu or dialog, such as the ~100 nodes of the command palette and the node picker; two of each "Add node …");
*validation* = the browser's own "fill in this field" on an empty required field.

| Screen | Controls | current | dead | dialog | disabled-explained | download | excluded | external | file-picker | gone | menu | navigation | repeat | request | state | validation |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Aiden panel (no model key) | 11 |  |  | 1 | 2 |  |  |  |  |  | 1 |  |  |  | 7 |  |
| Artifacts | 54 | 2 |  |  |  |  | 3 |  |  |  |  |  |  |  | 49 |  |
| Ask Aiden (chat screen, no model key) | 15 | 1 | 1 | 1 | 6 |  |  |  |  |  | 1 |  |  |  | 5 |  |
| Batteries | 16 |  |  |  | 2 |  | 3 |  |  |  |  |  |  |  | 11 |  |
| Components panel | 9 |  |  |  |  |  |  |  |  |  |  |  |  |  | 9 |  |
| Create project | 2 |  |  |  |  |  |  |  |  |  |  |  |  |  | 2 |  |
| Datasets panel | 2 |  |  |  |  |  |  |  | 1 |  |  |  |  |  | 1 |  |
| Deployments | 22 | 2 |  | 1 |  |  | 3 |  |  |  | 1 |  |  |  | 15 |  |
| Editor, Code view | 350 | 2 |  | 8 | 8 | 2 | 4 |  | 1 |  | 5 | 4 | 251 |  | 65 |  |
| Editor, Flow view and run bar | 32 | 4 |  | 1 |  |  | 2 | 1 |  |  | 2 | 1 |  |  | 21 |  |
| Files panel | 2 |  |  |  |  |  |  |  |  |  |  |  |  |  | 2 |  |
| History | 59 | 1 |  | 1 | 1 |  | 1 |  |  |  | 2 | 1 | 23 | 2 | 27 |  |
| Marketplace | 56 | 2 |  | 1 | 2 |  | 3 |  |  |  |  |  | 4 |  | 44 |  |
| Plans and perks | 14 |  |  |  | 5 |  | 3 |  |  |  |  |  |  | 1 | 5 |  |
| Project panel | 18 |  |  | 2 |  |  |  |  |  | 1 | 2 |  |  |  | 13 |  |
| Results | 21 | 1 |  | 1 |  |  | 1 |  |  |  | 2 | 2 |  |  | 14 |  |
| Sign-in | 4 |  |  |  |  |  |  | 1 |  |  |  |  |  |  | 2 | 1 |
| Welcome | 20 | 1 |  |  |  |  | 6 | 1 |  |  |  |  |  |  | 12 |  |
| Workspace chrome (top bar, rail, status bar, tabs) | 48 | 2 |  | 8 | 1 | 6 | 4 |  | 1 |  | 3 |  |  | 1 | 22 |  |
| **All** | **755** | **18** | **1** | **25** | **27** | **8** | **33** | **3** | **3** | **1** | **19** | **8** | **278** | **4** | **326** | **1** |

### Accepted (1)

- Ask Aiden (chat screen): button "Aiden. Press to power up the fire." — Little Fire's press flares the flame, a
  canvas animation. Under reduced motion (the matrix runs with it) the flame is redrawn only when its expression
  changes, so the press draws nothing: by design. Without reduced motion it flares (`e2e/flamebot.spec.ts`).
  Listed in `ALLOWED` in the spec, with the node picker's "Field metrics" row, whose name Playwright's
  accessibility snapshot does not print (the button has one: "Field metrics" and its description).

### Not reachable again after the screen was set up (1, checked by hand)

- Project panel: "Sort workflows: Last modified" › "Created" — choosing a sort renames the trigger ("Sort
  workflows: Created"), so the path no longer exists once an earlier click chose another order. Checked: each of
  the three orders re-sorts the list and renames the trigger.

### Disabled, with the reason shown (27)

- Aiden panel (no model key): button "New chat" — New chat
- Aiden panel (no model key): button "Send" — The assistant is not available
- Ask Aiden (chat screen, no model key): button "New chat" — Nothing to clear yet
- Ask Aiden (chat screen, no model key): button "Explain superposition with a two-qubit example" — The assistant is not available
- Ask Aiden (chat screen, no model key): button "Build me a Grover search over 3 qubits" — The assistant is not available
- Ask Aiden (chat screen, no model key): button "Write a Bell state circuit in Qiskit" — The assistant is not available
- Ask Aiden (chat screen, no model key): button "Design a VQE workflow for the H₂ molecule" — The assistant is not available
- Ask Aiden (chat screen, no model key): button "Send" — The assistant is not available
- Batteries: button "This is your plan" — Pick another plan to review the change
- Batteries: button "Send gift" — Enter who receives the gift first
- Editor, Code view: button "Move up: Already the first cell." — Already the first cell.
- Editor, Code view: button "Move down: Runs before Measure, which it feeds." — Runs before Measure, which it feeds.
- Editor, Code view: button "Move up: Runs after Grover Search, which feeds it." — Runs after Grover Search, which feeds it.
- Editor, Code view: button "Move down: Already the last cell." — Already the last cell.
- Editor, Code view: button "Run options" › menuitem "Run selected Ctrl+Enter" — Select a cell first
- Editor, Code view: button "Run options" › menuitem "Run before selected Ctrl+F8" — Select a cell first
- Editor, Code view: button "Run options" › menuitem "Run selected and after Ctrl+F10" — Select a cell first
- Editor, Code view: button "Run options" › menuitem "Interrupt Ctrl+M I" — Nothing is running
- History: button "Results" #2 — This run is blocked: it has no results
- Marketplace: checkbox "with PCA" — Only for datasets that fit the qubit count: turn on “fits” first
- Marketplace: button "Publish a dataset" › button "Next" — Choose a dataset and a version first
- Plans and perks: checkbox "Profile badge · not in your plan" — Not in your plan: compare plans above to see which one has it
- Plans and perks: checkbox "Animated profile ring · not in your plan" — Not in your plan: compare plans above to see which one has it
- Plans and perks: button "Aurora" — Not in your plan: compare plans above to see which one has it
- Plans and perks: button "Graphite" — Not in your plan: compare plans above to see which one has it
- Plans and perks: button "Paper" — Not in your plan: compare plans above to see which one has it
- Workspace chrome (top bar, rail, status bar, tabs): button "Deploy" › button "Deploy" — Deploying is unavailable here: Docker is not reachable from the API … (the server's own reason)

## Fixed in M9 (found by the matrix)

| Where | Was | Now |
|---|---|---|
| Sign-in (dev sign-in) | **Nothing could be typed**: the pixel planets' spark counter re-rendered the form in the input's capture phase and React put the empty value back | Fixed (bubble phase); every e2e-prod test signs in through it |
| Batteries: "Top up" | Only revealed "Payments are not enabled" | A plain note: buying batteries is not in this release (FEATURE_DISPOSITION A12) |
| Project / Components panels: "Collapse all" | Folded nothing (it folds the Files tree) | Only in the Files panel; disabled with a title when nothing is expanded |
| Project panel: a recent run | Opened its workflow, which was usually already open: nothing happened | Opens the workflow on its run History |
| Run bar: "Build: …" chip on the canvas | Switched to the canvas it was already on | Pressed when the canvas shows, with a title saying so |
| Deploy and Create dialogs: the submit button | Disabled with no reason | Title says why (no workflow, no name, no capacity) |
| Aiden: Send, the suggestions, Run it, New chat | Disabled with no reason | Title: assistant not available / type a message first / offer expired / nothing to clear |
| Marketplace: "with PCA"; Publish: Next | Disabled with no reason | Title: needs "fits" / what is missing |
| Batteries: "This is your plan", Send gift; Plans: the plan-gated perks | Disabled with no reason in the control | Title: pick another plan / only an admin can give / not in your plan |
| Code view: Run options (Interrupt, Run selected, …) | Disabled with no reason | Title: nothing is running / add a cell / select a cell |
| History: a failed run's Results | Disabled with no reason | Title: the run failed, it has no results |
| Chat screen: Memory, New chat (below 640 px) | The label was `display: none`, so the button had no name | `sr-only` |

## Owner decisions

- `frontend/src/components/auth/live-run.tsx` (FEATURE_DISPOSITION A12, "label it as an illustration") is no
  longer rendered anywhere: the sign-in screen shows the pixel planets. Nothing to label; the file can be deleted.
- The "Start" / "Classic" home layouts, the WebM export button and the plugin-slot registry listed in A12 are
  already gone from the code (no control left to check).
