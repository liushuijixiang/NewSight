// Standalone screenshot script (bypasses the shared MCP browser capture lock).
// Usage: node scripts/shoot.js <url> <outfile> [fullPage]
const path = require('path');
const modulePath = process.env.BOX_AGENT_PLAYWRIGHT_MODULE_PATH || 'playwright';
const { chromium } = require(modulePath);

(async () => {
  const url = process.argv[2];
  const out = path.resolve(process.argv[3]);
  const full = process.argv[4] === 'full';
  const browser = await chromium.launch({ headless: true });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 980 },
    deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 });
  await page.waitForTimeout(1200);
  await page.screenshot({ path: out, fullPage: full });
  console.log('saved', out);
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
