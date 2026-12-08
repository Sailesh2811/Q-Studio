const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('un.debug', () => vscode.debug.startDebugging(undefined, { type: 'x', name: 'y', request: 'launch' }));
  reg('un.webview', () => vscode.window.createWebviewPanel('t', 'T', 1, {}));
  reg('un.auth', () => vscode.authentication.getSession('github', []));
  reg('un.task', () => vscode.tasks.executeTask({}));
  reg('un.catch', () => { try { vscode.debug.startDebugging(); } catch (e) { return { name: e.name, code: e.code, message: e.message }; } });
  reg('un.vscodeopen', () => vscode.commands.executeCommand('vscode.open', vscode.Uri.file('/x')));
  reg('un.meta', () => {
    vscode.debug.registerDebugConfigurationProvider('mytype', { provideDebugConfigurations: () => [] });
    vscode.tasks.registerTaskProvider('mytask', { provideTasks: () => [], resolveTask: () => undefined });
    return 'registered';
  });
  reg('un.feature', () => ({ hasWebview: 'createWebviewPanel' in vscode.window, hasShow: 'showInformationMessage' in vscode.window }));
  reg('un.openExternal', () => vscode.env.openExternal(vscode.Uri.parse('https://example.com')));
  reg('un.secrets', () => context.secrets.get('k'));
  reg('un.unknown', () => vscode.window.notARealMember);
};
