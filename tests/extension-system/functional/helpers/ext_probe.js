'use strict';
// Probe harness: run ONE installed VS Code extension in the real Node host and print a JSON report.
//   node ext_probe.js --ext <folder> --ws <workspace> [--file name --lang id --text "..."] [--permission] [--wait ms]
// With --permission the host is started exactly like the backend supervisor starts it (OS-level permission model).
const fs = require('fs');
const os = require('os');
const path = require('path');

const args = process.argv.slice(2);
const opt = (name, dflt) => { const i = args.indexOf(`--${name}`); return i >= 0 ? args[i + 1] : dflt; };
const flag = (name) => args.includes(`--${name}`);

const REPO = path.resolve(__dirname, '..', '..', '..', '..');
const { HostClient, HOST_DIR } = require(path.join(REPO, 'vscode-host', 'test', 'helpers', 'client.js'));

(async () => {
  const folder = path.resolve(opt('ext'));
  const ws = path.resolve(opt('ws'));
  const manifest = JSON.parse(fs.readFileSync(path.join(folder, 'package.json'), 'utf8'));
  const id = `${manifest.publisher}.${manifest.name}`.toLowerCase();
  const storage = fs.mkdtempSync(path.join(os.tmpdir(), 'probe-st-'));
  const nodeArgs = flag('permission')
    ? ['--permission', `--allow-fs-read=${HOST_DIR}`, `--allow-fs-read=${folder}`, `--allow-fs-read=${ws}`, `--allow-fs-write=${ws}`,
      `--allow-fs-read=${storage}`, `--allow-fs-write=${storage}`, '--allow-worker', '--allow-child-process']
    : [];
  const report = { id, sandbox: flag('permission'), activate: null, diagnostics: [], unsupported: [], errors: [], log: [] };
  const c = new HostClient({ nodeArgs });
  c.start();
  await c.request('init', { workspaceRoot: ws, storagePath: storage, vscodeVersion: '1.100.0', locale: 'en' });
  await c.request('loadExtension', { id, path: folder, manifest, granted: ['network', 'process', 'workspace.write'] });
  try {
    const r = await c.request('activate', { id, reason: 'probe' });
    report.activate = { ok: true, ms: r.ms };
  } catch (e) {
    report.activate = { ok: false, message: String(e.message || e).slice(0, 400), stack: String((e.data && e.data.stack) || '').split('\n').slice(0, 4).join('\n') };
  }
  const file = opt('file');
  if (file && report.activate.ok) {
    const full = path.join(ws, file);
    const text = opt('text', fs.existsSync(full) ? fs.readFileSync(full, 'utf8') : '');
    fs.writeFileSync(full, text);
    const uri = `file:///${full.replace(/\\/g, '/')}`;
    await c.request('document', { op: 'open', uri, languageId: opt('lang', 'plaintext'), version: 1, text });
    const t0 = Date.now();
    const wait = Number(opt('wait', '15000'));
    while (Date.now() - t0 < wait) {
      const n = c.notifications.filter((m) => m.method === 'diagnostics' && m.params && m.params.diagnostics && m.params.diagnostics.length);
      if (n.length) { report.diagnostics = n[n.length - 1].params.diagnostics; break; }
      await new Promise((r) => setTimeout(r, 300));
    }
    if (!report.diagnostics.length) {
      const pd = await c.request('provideDiagnostics', { uri }).catch(() => ({ diagnostics: [] }));
      report.diagnostics = pd.diagnostics || [];
    }
  }
  for (const m of c.notifications) {
    const p = m.params || {};
    if (m.method === 'unsupported') report.unsupported.push(p.member);
    if (m.method === 'output' || m.method === 'log' || m.method === 'notification') {
      const text = String(p.text || p.message || '');
      if (/error|restricted|failed/i.test(text)) report.errors.push(text.slice(0, 500));
      report.log.push(text.slice(0, 200));
    }
  }
  await c.request('shutdown', {}).catch(() => {});
  process.stdout.write(`${JSON.stringify(report)}\n`);
  process.exit(0);
})().catch((e) => { process.stdout.write(`${JSON.stringify({ fatal: String(e && e.message || e) })}\n`); process.exit(1); });
