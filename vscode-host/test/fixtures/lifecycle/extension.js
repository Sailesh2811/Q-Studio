const vscode = require('vscode');
let activations = 0;
exports.activate = function (context) {
  activations++;
  const item = vscode.window.createStatusBarItem();
  item.text = 'lifecycle'; item.show();
  const coll = vscode.languages.createDiagnosticCollection('lc');
  coll.set(vscode.Uri.file('/virtual/lc.txt'), [new vscode.Diagnostic(new vscode.Range(0, 0, 0, 1), 'lc diag')]);
  const out = vscode.window.createOutputChannel('lc out');
  context.subscriptions.push(item, coll, out,
    vscode.commands.registerCommand('lc.count', () => activations),
    vscode.languages.registerHoverProvider('*', { provideHover: () => new vscode.Hover('hover!') }));
  return { activations };
};
exports.deactivate = function () { };
