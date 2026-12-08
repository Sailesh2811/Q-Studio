const vscode = require('vscode');
let count = 0;
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('hello.say', (who) => { count++; return 'Hello, ' + (who || 'world') + '! (' + count + ')'; }));
  context.subscriptions.push(vscode.commands.registerCommand('hello.echo', (...a) => a));
  context.subscriptions.push(vscode.commands.registerCommand('hello.uri', () => vscode.Uri.file('/tmp/x.txt')));
  context.subscriptions.push(vscode.commands.registerCommand('hello.state', async () => {
    const n = (context.globalState.get('n') || 0) + 1;
    await context.globalState.update('n', n);
    return { n, extensionPath: context.extensionPath, hasStorage: !!context.globalStorageUri };
  }));
  return { api: 'hello-exports', version: 1 };
};
exports.deactivate = function () { count = 0; };
