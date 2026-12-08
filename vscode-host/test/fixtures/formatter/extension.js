const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.languages.registerDocumentFormattingEditProvider('python', {
    provideDocumentFormattingEdits(doc, options) {
      const edits = [];
      for (let i = 0; i < doc.lineCount; i++) {
        const l = doc.lineAt(i);
        const trimmed = l.text.replace(/\s+$/, '');
        if (trimmed.length !== l.text.length) edits.push(vscode.TextEdit.delete(new vscode.Range(i, trimmed.length, i, l.text.length)));
      }
      return edits;
    },
  }));
};
