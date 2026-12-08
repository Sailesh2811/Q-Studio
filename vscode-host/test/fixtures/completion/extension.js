const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.languages.registerCompletionItemProvider({ language: 'python' }, {
    provideCompletionItems(doc, pos, token, ctx) {
      const prefix = doc.lineAt(pos.line).text.slice(0, pos.character);
      const it = new vscode.CompletionItem('print_hello', vscode.CompletionItemKind.Function);
      it.detail = 'prints hello';
      it.documentation = new vscode.MarkdownString('**prints** hello');
      it.insertText = new vscode.SnippetString('print($' + '{1:msg})');
      const it2 = new vscode.CompletionItem('prefix_' + prefix.length, vscode.CompletionItemKind.Variable);
      it2.detail = ctx.triggerCharacter || 'invoke';
      return new vscode.CompletionList([it, it2], false);
    },
  }, '.'));
};
