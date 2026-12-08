const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('rf.read', (file) => fs.readFileSync(file, 'utf8'));
  reg('rf.write', (file) => { fs.writeFileSync(file, 'x'); return 'written'; });
  reg('rf.readOwn', () => fs.readFileSync(path.join(context.extensionPath, 'package.json'), 'utf8').length);
  reg('rf.wsRead', async (p) => Buffer.from(await vscode.workspace.fs.readFile(vscode.Uri.file(p))).toString('utf8'));
};
