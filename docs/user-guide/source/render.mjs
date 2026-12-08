import { chromium } from 'playwright';
const dir = new URL('.', import.meta.url).pathname;
const b = await chromium.launch(); const p = await b.newPage();
await p.goto('file://' + dir + 'guide.html', { waitUntil: 'networkidle' });
await p.evaluate(() => document.fonts.ready);
const footer = '<div style="width:100%;font:8px Inter,sans-serif;color:#8a909b;padding:0 17mm;display:flex;justify-content:space-between"><span>Qaulium Studio · User guide</span><span class="pageNumber"></span></div>';
await p.pdf({ path: dir + 'body.pdf', format: 'A4', preferCSSPageSize: true, printBackground: true, displayHeaderFooter: true, headerTemplate: '<span></span>', footerTemplate: footer });
await p.pdf({ path: dir + 'cover.pdf', format: 'A4', preferCSSPageSize: true, printBackground: true, pageRanges: '1' });
await b.close();
