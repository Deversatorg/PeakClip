// Е0. Обязательный в выделенном CI-шаге; обычные Node-тесты могут идти без браузера.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { playwrightModule, startSite, fixture, mockHome, homeReady } = require('../../frontend/tools/browser/harness.cjs');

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

test('после перезагрузки форма и шапка восстанавливают один идущий прогон', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен; CI запускает с PEAKCLIP_BROWSER_SMOKE_REQUIRED=1'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const materialize = record => ({ status: record.response.status,
      body: JSON.parse(JSON.stringify(record.response.body).replaceAll('<uuid:1>', 'job-browser')
        .replaceAll('<ts>', '2026-10-21T19:00:00Z')) });
    const active = materialize(fixture('GET /api/jobs/active', 'running'));
    const running = materialize(fixture('GET /api/jobs/{job_id}', 'running'));
    const state = await mockHome(page, site.base, {
      'GET /api/jobs/active': active,
      'GET /api/jobs/job-browser': running,
    });
    for (let load = 0; load < 2; load++) {
      await page.goto(site.base, { waitUntil: 'domcontentloaded' });
      await homeReady(page, state);
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '72%');
      assert.equal(await page.locator('#status-section').isVisible(), true);
      assert.equal(await page.locator('#cancelBtn').isVisible(), true);
      assert.equal(await page.locator('.topnav__link.is-live').count(), 1);
      assert.match(await page.locator('#log').textContent(), /Клип 1 из 3: готов/);
    }
    const activeReads = state.seen.filter(r => r.path === '/api/jobs/active');
    assert.ok(activeReads.length <= 2, `два экрана сделали лишний поиск: ${activeReads.length}`);
    assert.ok(state.seen.some(r => r.path === '/api/jobs/job-browser' && r.query.log_from === '0'));
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});
