const vscode = require('vscode');
exports.activate = function (context) {
  context.subscriptions.push(vscode.commands.registerCommand('big.ws', async () => {
    const files = await vscode.workspace.findFiles('**/*.txt');
    const rel = files.map((f) => vscode.workspace.asRelativePath(f)).sort();
    const root = vscode.workspace.workspaceFolders[0].uri;
    const folder = vscode.workspace.getWorkspaceFolder(files[0]);
    const doc = await vscode.workspace.openTextDocument(files[0]);
    const target = vscode.Uri.joinPath(root, 'out', 'w.bin');
    await vscode.workspace.fs.createDirectory(vscode.Uri.joinPath(root, 'out'));
    await vscode.workspace.fs.writeFile(target, new TextEncoder().encode('abc'));
    const st = await vscode.workspace.fs.stat(target);
    const dir = await vscode.workspace.fs.readDirectory(vscode.Uri.joinPath(root, 'out'));
    await vscode.workspace.fs.delete(target);
    let missing;
    try { await vscode.workspace.fs.stat(target); } catch (e) { missing = e.code; }
    return { rel, folder: folder && folder.name, firstText: doc.getText(), size: st.size, type: st.type, dir, missing, env: [vscode.env.appName, vscode.env.uriScheme] };
  }));
};
