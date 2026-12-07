// End-to-end UI check: full text via 直答, placeholder gone, read item removed
// on switch, external item inline. Uses local Chrome; falls back to bundled.
import { pathToFileURL } from 'node:url';
const modRaw = process.env.BOX_AGENT_PLAYWRIGHT_MODULE_PATH || 'playwright';
const mod = modRaw.includes(':') && !modRaw.startsWith('file:')
  ? pathToFileURL(modRaw).href : modRaw;
const pw = await import(mod);
const chromium = pw.chromium || (pw.default && pw.default.chromium);

const candidates = [
  process.env.NS_CHROME,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].filter(Boolean);

let browser = null;
for (const exe of candidates) {
  try { browser = await chromium.launch({ headless: true, executablePath: exe }); break; }
  catch (e) { /* try next */ }
}
if (!browser) browser = await chromium.launch({ headless: true });

const p = await browser.newPage({ viewport: { width: 1600, height: 950 }, deviceScaleFactor: 1 });
const errs = [];
p.on('console', (m) => { if (m.type() === 'error') errs.push(m.text().slice(0, 160)); });
p.on('pageerror', (e) => errs.push('PAGEERR ' + e.message.slice(0, 160)));

await p.goto('http://127.0.0.1:8787/', { waitUntil: 'networkidle', timeout: 60000 });
await p.waitForTimeout(2500);

const out = {};
out.entries = await p.evaluate(() => document.querySelectorAll('.entry').length);
const firstId = await p.evaluate(() => (document.querySelector('.entry') || {}).dataset?.id);
out.firstId = firstId;

// open first entry, wait for 直答 expansion
await p.locator('.entry').first().click();
await p.waitForFunction(() => {
  const d = document.querySelector('.doc-body');
  return d && d.textContent.length > 400;
}, { timeout: 60000 }).catch(() => {});
out.afterOpen = await p.evaluate(() => ({
  readerEmptyVisible: (() => {
    const n = document.querySelector('#reader-empty');
    return n && getComputedStyle(n).display !== 'none' && !n.hidden;
  })(),
  readerEmptyBox: (() => {
    const n = document.querySelector('#reader-empty');
    const b = n.getBoundingClientRect();
    return { w: Math.round(b.width), h: Math.round(b.height) };
  })(),
  docBodyLen: ((document.querySelector('.doc-body') || {}).textContent || '').length,
  notice: ((document.querySelector('.doc-notice') || {}).textContent || '').slice(0, 24),
  contentKindFull: ((document.querySelector('.doc-body') || {}).textContent || '').length > 400,
}));

// switch to a second entry -> first should leave the (reloaded) list
const secondId = await p.evaluate(() => {
  const rows = [...document.querySelectorAll('.entry')];
  const r = rows.find((x) => x.dataset.id && !x.classList.contains('is-active'));
  return r ? r.dataset.id : null;
});
if (secondId) {
  await p.locator('.entry[data-id="' + (window.CSS ? secondId : secondId) + '"]').first()
    .click().catch(async () => {
      await p.evaluate((id) => {
        const r = [...document.querySelectorAll('.entry')].find((x) => x.dataset.id === id);
        if (r) r.click();
      }, secondId);
    });
  await p.waitForTimeout(3500);
  out.afterSwitch = await p.evaluate((prev) => ({
    prevStillInList: !!document.querySelector('.entry[data-id="' + CSS.escape(prev) + '"]'),
    readerOpen: !document.querySelector('#reader-doc').hidden,
  }), firstId);
}

// external view inline
await p.evaluate(() => document.querySelector('[data-view="external"]').click());
await p.waitForTimeout(2000);
const extN = await p.evaluate(() => document.querySelectorAll('.entry').length);
out.extEntries = extN;
if (extN > 0) {
  await p.locator('.entry').first().click();
  await p.waitForTimeout(3000);
  out.extInline = await p.evaluate(() => ({
    navigated: false,
    docLen: ((document.querySelector('.doc-body') || {}).textContent || '').length,
    title: ((document.querySelector('.doc-title') || {}).textContent || '').slice(0, 30),
  }));
}

out.consoleErrors = errs;
console.log(JSON.stringify(out, null, 1));
await p.screenshot({ path: 'docs/screenshots/_diag_full.png', fullPage: false });
await browser.close();
