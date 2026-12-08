const vscode = require('vscode');
exports.activate = function (context) {
  const changes = [];
  context.subscriptions.push(vscode.workspace.onDidChangeConfiguration((e) => changes.push(e.affectsConfiguration('qcfg.greeting'))));
  context.subscriptions.push(vscode.commands.registerCommand('cfg.read', () => {
    const c = vscode.workspace.getConfiguration('qcfg');
    return { greeting: c.get('greeting'), count: c.get('count'), flag: c.get('flag'), missing: c.get('nothing', 'dflt'), has: c.has('greeting'), nested: c.get('nested'), inspect: c.inspect('greeting'), changes };
  }));
  context.subscriptions.push(vscode.commands.registerCommand('cfg.write', async () => {
    await vscode.workspace.getConfiguration('qcfg').update('greeting', 'updated', vscode.ConfigurationTarget.Workspace);
    return vscode.workspace.getConfiguration('qcfg').get('greeting');
  }));
};
