const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('loop.spin', () => { for (;;) { /* never returns */ } });
  reg('loop.busy', (ms) => { const end = Date.now() + ms; while (Date.now() < end) { /* block */ } return 'done'; });
  reg('loop.hang', () => new Promise(() => {}));
  reg('loop.ok', () => 'alive');
};
