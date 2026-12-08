const vscode = require('vscode');
exports.activate = function (context) {
  const data = { Fruits: ['apple', 'pear'], Veg: ['kale'] };
  const em = new vscode.EventEmitter();
  const provider = {
    onDidChangeTreeData: em.event,
    getChildren(el) { return el ? data[el] || [] : Object.keys(data); },
    getTreeItem(el) {
      const isGroup = !!data[el];
      const t = new vscode.TreeItem(el, isGroup ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.None);
      if (!isGroup) t.command = { command: 'tree.pick', title: 'Pick', arguments: [el] };
      t.contextValue = isGroup ? 'group' : 'leaf';
      return t;
    },
  };
  context.subscriptions.push(vscode.window.createTreeView('qtest.tree', { treeDataProvider: provider }));
  context.subscriptions.push(vscode.commands.registerCommand('tree.add', (name) => { data.Fruits.push(name); em.fire(); }));
};
