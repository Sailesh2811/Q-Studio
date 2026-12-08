const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('tc.sync', () => { throw new Error('sync boom'); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.reject', async () => { throw new Error('async boom'); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.timer', () => { setTimeout(() => { throw new Error('timer boom'); }, 10); return 'scheduled'; }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.floating', () => { Promise.reject(new Error('floating rejection')); return 'scheduled'; }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.ok', () => 'fine'));
  context.subscriptions.push(vscode.commands.registerCommand('tc.exit', () => { process.exit(3); }));
  context.subscriptions.push(vscode.commands.registerCommand('tc.stdout', () => { process.stdout.write('NOT PROTOCOL\n'); console.error('to stderr via console'); return 'written'; }));
};
