const vscode = require('vscode');
exports.activate = function () {
  vscode.commands.registerCommand('ta.partial', () => 1); // must be cleaned up when activation fails
  throw new Error('activation exploded');
};
