const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('oom.eat', () => { const keep = []; for (;;) keep.push(new Array(1e6).fill(Math.random())); }));
};
