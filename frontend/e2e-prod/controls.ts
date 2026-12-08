/**
 * Every control in the Code view (and the run bar above it) that the notebook
 * matrix covers. notebook-matrix.spec.ts fails when the rendered view has a
 * `data-control` that is not listed here: a new control needs a test.
 * Entries ending in ".*" cover a family (one per menu item, rail panel, …).
 */
export const CONTROLS: string[] = [
  // Toolbar
  "nb.toolbar.commands",
  "nb.toolbar.code",
  "nb.toolbar.code.*",
  "nb.toolbar.text",
  "nb.toolbar.run",
  "nb.toolbar.run.*",
  "nb.toolbar.copy",
  "nb.toolbar.copy.*",
  // Rail
  "nb.rail.*",
  // Output
  "nb.output.menu",
  "nb.output.collapse",
  "nb.output.copy",
  "nb.output.clear",
  "nb.output.expand",
  "nb.output.panel",
  "nb.output.panel.close",
  "nb.output.save",
  "nb.output.timestamps",
  "nb.output.more",
  "nb.output.fix",
  "nb.fix.show",
  "nb.fix.add-secret",
  // Find and replace
  "find.query",
  "find.replacement",
  "find.case",
  "find.word",
  "find.regex",
  "find.scope.*",
  "find.result",
  "find.replace-one",
  "find.replace-all",
  // Snippets
  "snippets.search",
  "snippets.insert",
  "snippets.save",
  "snippets.save.title",
  "snippets.save.confirm",
  "snippets.delete",
  // Variables
  "variables.jump",
  "variables.artifacts",
  // Secrets
  "secrets.name",
  "secrets.value",
  "secrets.notebook",
  "secrets.notebook.new",
  "secrets.save",
  "secrets.delete",
  // Files
  "files.upload",
  "files.branch",
  "files.open",
  "files.insert",
  "files.download",
  // Data
  "data.dataset",
  "data.version",
  // Run bar
  "runbar.build",
  "runbar.checks",
  "runbar.results",
  "runbar.history",
  "runbar.history.rerun",
  "runbar.view",
  "runbar.view.*",
  "runbar.fidelity",
  "runbar.compiler",
  "runbar.compiler.choice",
  "runbar.compiler.compare",
  "runbar.cost",
  "runbar.drawer",
  "runbar.overflow",
  "runbar.overflow.*",
  "runbar.run",
  // Canvas fixes (the build check's fix buttons on the canvas)
  "canvas.fix.*",
  // Checks report
  "checks.show",
  "checks.inspect",
  "checks.option.*",
];

export function listed(id: string): boolean {
  return CONTROLS.some((c) =>
    c.endsWith(".*") ? id.startsWith(c.slice(0, -1)) : c === id,
  );
}
