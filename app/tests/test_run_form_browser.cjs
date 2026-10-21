// Е0. Обязательный в выделенном CI-шаге; обычные Node-тесты могут идти без браузера.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { playwrightModule, startSite, mockHome, homeReady } = require('../../frontend/tools/browser/harness.cjs');

test('главная и предпросмотр источника работают с API из эталонов', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const state = await mockHome(page, site.base);
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('label').filter({ has: page.locator('input[name="platform"][value="youtube"]') }).click();
    const url = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
    const preview = page.waitForResponse(r => new URL(r.url()).pathname === '/api/youtube/info');
    await page.locator('#url').fill(url);
    await preview;
    await page.waitForFunction(() => !document.querySelector('#quotaLine').hidden);
    assert.equal(await page.locator('#url').inputValue(), url);
    assert.ok(state.seen.some(r => r.path === '/api/youtube/info' && r.query.url === url));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});
