const vscode = require('vscode');
function lint(doc) {
  const out = [];
  const lines = doc.getText().split('\n');
  lines.forEach((text, i) => {
    let idx = text.indexOf('TODO');
    if (idx >= 0) { const d = new vscode.Diagnostic(new vscode.Range(i, idx, i, idx + 4), 'TODO found', vscode.DiagnosticSeverity.Warning); d.source = 'lint'; d.code = 'todo'; out.push(d); }
    idx = text.indexOf('FIXME');
    if (idx >= 0) { const d = new vscode.Diagnostic(new vscode.Range(i, idx, i, idx + 5), 'FIXME found', vscode.DiagnosticSeverity.Error); d.source = 'lint'; d.code = 'fixme'; out.push(d); }
  });
  return out;
}
exports.activate = function (context) {
  const coll = vscode.languages.createDiagnosticCollection('lint');
  context.subscriptions.push(coll);
  const run = (doc) => coll.set(doc.uri, lint(doc));
  vscode.workspace.textDocuments.forEach(run);
  context.subscriptions.push(vscode.workspace.onDidOpenTextDocument(run));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument((e) => run(e.document)));
  context.subscriptions.push(vscode.workspace.onDidCloseTextDocument((d) => coll.delete(d.uri)));
  context.subscriptions.push(vscode.languages.registerCodeActionsProvider('plaintext', {
    provideCodeActions(doc, range, ctx) {
      return ctx.diagnostics.filter((d) => d.code === 'todo').map((d) => {
        const a = new vscode.CodeAction('Replace TODO', vscode.CodeActionKind.QuickFix);
        a.edit = new vscode.WorkspaceEdit();
        a.edit.replace(doc.uri, d.range, 'DONE');
        a.diagnostics = [d];
        a.isPreferred = true;
        return a;
      });
    },
  }));
  context.subscriptions.push(vscode.commands.registerCommand('diag.fakeMany', (n) => {
    for (let i = 0; i < n; i++) coll.set(vscode.Uri.file('/virtual/f' + (i % 10) + '.txt'), [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), 'd' + i)]);
    return n;
  }));
  context.subscriptions.push(vscode.commands.registerCommand('diag.applyEdit', async () => {
    const doc = vscode.workspace.textDocuments[0];
    const we = new vscode.WorkspaceEdit();
    we.insert(doc.uri, new vscode.Position(0, 0), 'X');
    const ok = await vscode.workspace.applyEdit(we);
    return { ok, text: doc.getText() };
  }));
};
