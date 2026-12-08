const vscode = require('vscode');
exports.activate = function (context) {
  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 10);
  item.text = '$(rocket) ready';
  item.tooltip = 'Status tooltip';
  item.command = 'status.click';
  item.show();
  context.subscriptions.push(item);
  const out = vscode.window.createOutputChannel('Status Channel');
  out.appendLine('status extension started');
  context.subscriptions.push(out);
  context.subscriptions.push(vscode.commands.registerCommand('status.click', () => { item.text = 'clicked'; out.appendLine('clicked'); console.log('console from extension'); return 'ok'; }));
  context.subscriptions.push(vscode.commands.registerCommand('status.ask', async () => {
    const choice = await vscode.window.showInformationMessage('Proceed?', 'Yes', 'No');
    const pick = await vscode.window.showQuickPick(['a', 'b'], { placeHolder: 'pick' });
    const input = await vscode.window.showInputBox({ prompt: 'name' });
    return { choice, pick, input };
  }));
  context.subscriptions.push(vscode.commands.registerCommand('status.warn', () => { vscode.window.showWarningMessage('careful'); return true; }));
  context.subscriptions.push(vscode.commands.registerCommand('status.progress', () => vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Working' }, async (p) => { p.report({ message: 'half', increment: 50 }); return 'finished'; })));
};
