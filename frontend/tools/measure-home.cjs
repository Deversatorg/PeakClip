// Production build only. Cold Chromium contexts, same mocked API as the smoke.
// Example: node tools/measure-home.cjs --frontend /path/to/baseline/frontend --label 1c706e7 --out report.json
const { parseArgs } = require('node:util');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const assert = require('node:assert/strict');
const { FRONTEND, playwrightModule, startSite, mockHome, homeReady } = require('./browser/harness.cjs');
const { values } = parseArgs({ options: {
  frontend: { type: 'string', default: FRONTEND }, label: { type: 'string', default: 'working-tree' },
  out: { type: 'string' }, runs: { type: 'string', default: '3' },
  'run-form': { type: 'string', default: 'legacy' },
} });

async function main() {
  const count = Number(values.runs);
  const runForm = values['run-form'];
  assert.ok(Number.isInteger(count) && count > 0 && count <= 20, '--runs: 1..20');
  assert.ok(['legacy', 'react'].includes(runForm), '--run-form: legacy or react');
  assert.ok(fs.existsSync(path.join(values.frontend, 'dist/index.html')), 'Сначала npm run build');
  const playwright = playwrightModule();
  assert.ok(playwright, 'Установите Playwright и Chromium');
  const site = await startSite({ frontend: values.frontend, preview: true });
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const runs = [];
    for (let i = 0; i < count; i++) {
      const context = await browser.newContext({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
      try {
        const page = await context.newPage();
        const cdp = await context.newCDPSession(page);
        await cdp.send('Network.enable');
        await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
        const resources = new Map();
        cdp.on('Network.responseReceived', e => resources.set(e.requestId, { url: e.response.url, type: e.type, bytes: 0,
          encoding: Object.entries(e.response.headers).find(([k]) => k.toLowerCase() === 'content-encoding')?.[1] ?? 'identity' }));
        cdp.on('Network.loadingFinished', e => { const r = resources.get(e.requestId); if (r) r.bytes = e.encodedDataLength; });
        const state = await mockHome(page, site.base);
        await page.goto(`${site.base}/?runForm=${runForm}`, { waitUntil: 'domcontentloaded' });
        if (runForm === 'legacy') await homeReady(page, state);
        else {
          await page.locator('#react-run-shell').waitFor();
          const required = ['/api/health', '/api/auth/me', '/api/account/quota', '/api/jobs/active'];
          const deadline = Date.now() + 10_000;
          while (!required.every(path => state.seen.some(request => request.path === path))) {
            if (Date.now() >= deadline) throw new Error(`React home requests incomplete: ${JSON.stringify(state.seen)}; ${state.errors}`);
            await new Promise(resolve => setTimeout(resolve, 25));
          }
        }
        const readyMs = await page.evaluate(() => performance.now());
        // Фиксированное окно после готовности: не ждём networkidle (опрос и видео).
        await page.waitForTimeout(1000);
        assert.deepEqual(state.errors, []);
        assert.deepEqual(state.unexpected, []);
        const timing = await page.evaluate(() => ({
          domContentLoadedMs: performance.getEntriesByType('navigation')[0].domContentLoadedEventEnd,
          fcpMs: performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? null,
        }));
        const assets = [...resources.values()].filter(r => r.url.startsWith(site.base) && !new URL(r.url).pathname.startsWith('/api/'));
        const bytes = types => assets.filter(r => types.includes(r.type)).reduce((sum, r) => sum + r.bytes, 0);
        runs.push({ readyMs: Math.round(readyMs), ...timing, scriptBytes: bytes(['Script']), cssBytes: bytes(['Stylesheet']),
          mediaBytes: bytes(['Media']), totalBytes: assets.reduce((n, r) => n + r.bytes, 0), requests: assets.length,
          assets: assets.map(r => ({ path: new URL(r.url).pathname, type: r.type, bytes: r.bytes, encoding: r.encoding })) });
      } finally { await context.close(); }
    }
    const median = key => runs.map(r => r[key]).sort((a,b) => a-b)[Math.floor(runs.length / 2)];
    const report = { label: values.label, runForm, measuredAt: new Date().toISOString(), node: process.version,
      chromium: browser.version(), os: `${os.platform()} ${os.release()}`, viewport: '1365x900',
      method: `Vite preview; cold context; HTTP localhost, server compression (see assets.encoding), no throttling; API fixtures; external network blocked; ready = ${runForm} form + initial health/me/quota/active-job requests; bytes = completed CDP transfers through ready + 1s (including headers), no API; not a production-network benchmark`,
      runs, median: Object.fromEntries(['readyMs', 'scriptBytes', 'cssBytes', 'totalBytes'].map(k => [k, median(k)])) };
    if (values.out) fs.writeFileSync(values.out, JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify(report, null, 2));
  } finally { await browser?.close(); await site.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
