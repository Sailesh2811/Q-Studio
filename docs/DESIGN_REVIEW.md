# Design review: extensions

Status: one review, 2026-11-24, run with the `better-interface` skill (it routes to the `better-*` domain
skills).

## Scope and coverage

**Scope.** One complete flow: adding and using the bundled extensions. That is:
- the first-run "Add extensions" dialog (`frontend/src/components/extensions/bundled-extensions.tsx`);
- Extensions → Included (the same file, in `extensions-page.tsx`);
- the extension views, all of which are built on the shared kit (`extensions/_shared/ui/kit.js`,
  `style.css`).

States inspected: initial, selected, installing, installed, failed install (from the tests), and a
command running, done or failed.

**Not in this review:** the start-up screen (`desktop/splash/`) and the update prompt
(`frontend/src/components/updates/update-prompt.tsx`). The only change to the update prompt was its
progress bar, which now uses the native `<progress>` element.

**Stack.** React 19, Tailwind and the app's tokens (`bg-panel`, `text-muted-foreground`, `bg-accent`) for the
dialog and tabs. Plain DOM with CSS variables in a sandboxed frame for the extension views. Project
conventions read: `CLAUDE.md`, `docs/DESIGN.md` (one teal accent, a neutral ramp, hairlines).

| Domain | Evidence inspected | Result |
| --- | --- | --- |
| Accessibility | `kit.js` input/label/tab code; `bundled-extensions.tsx` controls; the rendered frame (labels and ids read from the DOM) | 1 HIGH (fixed), 1 LOW |
| Layout | — | Not reviewed: limited to the three domains with the most user impact this round |
| Writing | Every string in `bundled-extensions.tsx` and the kit's status texts | 1 HIGH (fixed) |
| Typography | — | Not reviewed (same reason) |
| Colors | — | Not reviewed: contrast of the kit's `--faint` text was not measured |
| UI | `kit.js` run button | 1 LOW (fixed) |
| Motion | — | Not reviewed. The kit has no animation and the dialog uses the app's own Dialog. |

## Findings

| Severity | Domain | Location | Before | After | Why |
| --- | --- | --- | --- | --- | --- |
| HIGH | Accessibility | `extensions/_shared/ui/kit.js:144` (`input`) | ``const id = `in-${spec.name}`;`` with `<label for={id}>`. Tabs reuse names (`target`, `level`, `stage`) | ``const id = `in-${tabId}-${spec.name}`;`` | Duplicate ids: every later tab's `<label for>` pointed at the first tab's hidden control, so those controls had no accessible name (WCAG 4.1.2, 1.3.1). This hit every extension view with more than one tab. |
| HIGH | Writing | `bundled-extensions.tsx` (`Row`) | "Its package is missing from the installation." | "Its package is missing from this installation. Reinstall Qaulium Studio to restore it." | The error named no way to recover |
| LOW | Accessibility | `kit.js` (`mount`, tablist) | `role="tab"` buttons that are reached with Tab only | Arrow-key movement with roving `tabindex` (APG tabs pattern) | A convention, not a WCAG failure: every tab is reachable and works from the keyboard. Open. |
| LOW | UI | `kit.js` (`run`) | The run button stays enabled while a command runs | Fixed alongside the HIGH findings: the button is disabled while its command runs | A second click started a second, identical run |

## Verification

Passed:
- **Labels after the fix.** Playwright on a scratch server with the seven extensions: Reliability
  Analyzer → Resources tab. Every visible control reports one label with its own text
  (`in-resources-target: "Target"`, `in-resources-level: "Optimisation level"`, …). The frame has 0
  duplicate ids.
- **First-run dialog.** Playwright on a fresh home:
  - the dialog is shown once, with Quantum Architect pre-selected;
  - installing two extensions reports "Installed 2 of 2.";
  - after a reload the dialog is gone;
  - no console errors and no requests leave the machine.
- **Unit tests.** `src/components/extensions/__tests__/bundled-extensions.test.tsx` covers the
  pre-selection, the granted permissions sent and marking the step done.
- **Static checks.** `npx biome lint` and `npm run type-check` pass.

Not verified:
- contrast of `--faint` text on `--bg` in the kit (colors domain not reviewed);
- 320px and 200% zoom reflow of the extension views (layout domain not reviewed);
- screen-reader announcement order of the dialog's `<output>` progress.

## Verdict

`Approve` for Accessibility, Writing and UI: no HIGH findings remain. Not reviewed: Layout, Typography,
Colors, Motion.
