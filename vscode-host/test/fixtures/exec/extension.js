const vscode = require('vscode');
exports.activate = function (context) {
  const reg = (id, fn) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));
  reg('ex.exec', () => new Promise((resolve, reject) => {
    const cp = require('child_process');
    cp.exec('node -e "console.log(1)"', (err, out) => (err ? reject(err) : resolve(String(out).trim())));
  }));
  reg('ex.spawn', () => require('node:child_process').spawnSync('node', ['-e', '1']).status);
  reg('ex.http', () => { require('http').get('http://127.0.0.1:1/').on('error', () => {}); return 'started'; });
  reg('ex.fetch', () => fetch('http://127.0.0.1:1/').then(() => 'fetched', () => 'fetch-attempted'));
  reg('ex.env', () => Object.keys(process.env));
  reg('ex.pure', () => require('net').isIP('127.0.0.1'));
};
