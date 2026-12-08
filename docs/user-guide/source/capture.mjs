// Takes every screenshot for the user guide from a fresh profile, and records where the highlighted controls
// are (in CSS pixels of a 1440x900 window) so the guide can draw numbered markers on them.
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = new URL('./final/', import.meta.url).pathname;
fs.mkdirSync(OUT, { recursive: true });
const marks = {};
const b = await chromium.launch();
const p = await (await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })).newPage();
const base = 'http://127.0.0.1:52100';
let pending = [];

async function mark(n, loc) {
  try {
    const box = await loc.first().boundingBox();
    if (box) pending.push({ n, x: box.x, y: box.y, w: box.width, h: box.height });
    else console.log('  no box for mark', n);
  } catch (e) { console.log('  mark failed', n, String(e).split('\n')[0]); }
}
async function shot(name) {
  await p.screenshot({ path: OUT + name + '.png' });
  marks[name] = pending; pending = [];
  console.log('shot', name);
}
async function step(label, fn) {
  try { await fn(); } catch (e) { console.log('STEP FAILED', label, String(e).split('\n')[0]); pending = []; }
}
const btn = (name, exact = true) => p.getByRole('button', { name, exact });
const wait = ms => p.waitForTimeout(ms);

// 1. Start screen
await step('start', async () => {
  await p.goto(base + '/', { waitUntil: 'networkidle' }); await wait(2500);
  await mark(1, btn('Create new project'));
  await mark(2, p.getByRole('button', { name: 'Featured' }));
  await mark(3, p.getByRole('button').filter({ hasText: 'GHZ state' }));
  await shot('01-start');
});
await step('all examples', async () => {
  await btn('Show all 62 examples').click(); await wait(2000);
  await shot('02-all-examples');
  await p.goto(base + '/', { waitUntil: 'networkidle' }); await wait(1500);
});

// 2. Open an example and run it
await step('open ghz', async () => {
  await p.getByRole('button').filter({ hasText: 'GHZ state' }).first().click(); await wait(3000);
  await mark(1, p.locator('.react-flow__node').filter({ hasText: 'GHZ state' }));
  await mark(2, p.locator('.react-flow__node').filter({ hasText: 'MEASURE' }));
  await mark(3, p.locator('[data-control="runbar.run"]'));
  await mark(4, btn('Results'));
  await mark(5, p.getByText('Recent runs'));
  await shot('03-example-open');
});
await step('run ghz', async () => {
  await p.locator('[data-control="runbar.run"]').click(); await wait(12000);
  await mark(1, btn('Run workflow'));
  await mark(2, p.locator('select').first());
  await mark(3, p.locator('input[type=number]').first());
  await shot('04-run-panel');
});
await step('results ghz', async () => {
  await btn('Results').click(); await wait(2500);
  await mark(1, p.getByText('Measurement distribution'));
  await mark(2, p.getByText('Stages', { exact: true }));
  await mark(3, p.getByText('Plan', { exact: true }));
  await shot('05-results');
});
await step('history', async () => {
  await btn('History').click(); await wait(2500);
  await shot('06-history');
  await p.keyboard.press('Escape'); await wait(500);
});
await step('view menu', async () => {
  await p.getByRole('button', { name: /· Results/ }).click(); await wait(1200);
  await mark(1, p.getByText('Canvas / notebook'));
  await shot('06b-view-menu');
  await p.getByText('Canvas / notebook').click(); await wait(2000);
});
await step('code view', async () => {
  await btn('Code').click(); await wait(2500);
  await mark(1, btn('Code'));
  await shot('07-code');
  await btn('Flow').click(); await wait(1500);
});
await step('circuit view', async () => {
  await btn('Circuit').last().click(); await wait(2500);
  await mark(1, btn('Circuit').last());
  await shot('08-circuit');
  await btn('Compact').last().click(); await wait(1000);
});
await step('file menu', async () => {
  await btn('File').click(); await wait(1200);
  await shot('09-file-menu');
  await p.keyboard.press('Escape'); await wait(500);
});
await step('batteries', async () => {
  await p.getByRole('button').filter({ hasText: '500' }).first().click(); await wait(1500);
  await shot('10-batteries');
  await p.keyboard.press('Escape'); await wait(500);
});

// 3. Build your own workflow
await step('new project', async () => {
  await p.goto(base + '/', { waitUntil: 'networkidle' }); await wait(1500);
  await btn('Create new project').click(); await wait(1500);
  await p.locator('input').first().fill('My first project'); await wait(300);
  await mark(1, p.locator('input').first());
  await mark(2, btn('Create project'));
  await shot('11-name-project');
  await btn('Create project').click(); await wait(3000);
  await mark(1, btn('New workflow').first());
  await shot('12-empty-project');
});
await step('new workflow', async () => {
  await btn('New workflow').first().click(); await wait(2500);
  await mark(1, p.getByLabel('Components'));
  await shot('13-new-workflow');
});
const pane = p.locator('.react-flow__pane');
const ghz = p.locator('.react-flow__node').filter({ hasText: 'GHZ state' });
const meas = p.locator('.react-flow__node').filter({ hasText: 'MEASURE' });
await step('components', async () => {
  await p.getByLabel('Components').click(); await wait(1500);
  await shot('14-components');
  await p.getByPlaceholder('Search components').fill('ghz'); await wait(1000);
  await mark(1, p.getByPlaceholder('Search components'));
  await mark(2, p.locator('[draggable=true]').filter({ hasText: /GHZ state/ }));
  await shot('15-search-ghz');
});
await step('drag blocks', async () => {
  await p.locator('[draggable=true]').filter({ hasText: /GHZ state/ }).first().dragTo(pane, { targetPosition: { x: 300, y: 300 } }); await wait(1500);
  await p.getByPlaceholder('Search components').fill('measure'); await wait(800);
  await p.locator('[draggable=true]').filter({ hasText: /^\s*Measure\s*$/ }).first().dragTo(pane, { targetPosition: { x: 700, y: 300 } }); await wait(1500);
  const mt = await meas.getByText('Measure', { exact: true }).boundingBox();
  await p.mouse.move(mt.x + 10, mt.y + 5); await p.mouse.down(); await p.mouse.move(mt.x + 90, mt.y + 40, { steps: 12 }); await p.mouse.up(); await wait(800);
  await fit();
  await mark(1, ghz); await mark(2, meas);
  await mark(3, p.getByText('1 problem in this graph'));
  await shot('16-two-blocks');
});
async function fit() { await p.getByLabel('Fit to view').first().click(); await wait(900); }
async function connect() {
  const a = await ghz.locator('.react-flow__handle.source').first().boundingBox();
  const c = await meas.locator('.react-flow__handle.target').first().boundingBox();
  await p.mouse.move(a.x + a.width / 2, a.y + a.height / 2); await p.mouse.down();
  await p.mouse.move(c.x + c.width / 2, c.y + c.height / 2, { steps: 20 }); await p.mouse.up(); await wait(1200);
}
await step('mismatch', async () => {
  await connect();
  await mark(1, p.getByText(/Width mismatch/));
  await shot('17-mismatch');
});
await step('inspector', async () => {
  await meas.getByText('Measure', { exact: true }).click(); await wait(1200);
  const n = p.getByLabel('n', { exact: true });
  await n.first().fill('3'); await n.first().press('Enter'); await wait(1500);
  await fit();
  await mark(1, n);
  await mark(2, meas);
  await shot('18-inspector');
  await btn('Close inspector').click(); await wait(800);
});
await step('connected', async () => {
  await connect(); await wait(1000); await fit();
  await mark(1, p.locator('.react-flow__edge').first());
  await mark(2, p.getByRole('button', { name: /^Build:/ }));
  await mark(3, p.locator('[data-control="runbar.run"]'));
  await shot('19-connected');
});
await step('run own', async () => {
  await p.locator('[data-control="runbar.run"]').click(); await wait(12000);
  await btn('Results').click(); await wait(2500);
  await mark(1, p.getByText('Measurement distribution'));
  await shot('20-own-results');
});

// 4. Other places
for (const [label, name] of [['Marketplace', '21-marketplace'], ['Datasets', '22-datasets'], ['Artifacts', '23-artifacts'], ['Files', '24-files']]) {
  await step(label, async () => { await p.getByLabel(label, { exact: true }).first().click(); await wait(2500); await shot(name); });
}
await step('project switcher', async () => {
  await p.getByRole('button').filter({ hasText: 'My first project' }).first().click(); await wait(1200);
  await shot('25-project-switcher');
  await p.keyboard.press('Escape');
});

fs.writeFileSync(OUT + 'marks.json', JSON.stringify(marks, null, 1));
await b.close();
