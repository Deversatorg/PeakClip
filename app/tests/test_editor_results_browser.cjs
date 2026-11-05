// Stage 5.7 E: record result delivery and selection before removing the bridges.
const { test, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const recorded = {};
after(() => {
  if (process.env.DUMP_EDITOR_RESULTS) fs.writeFileSync(process.env.DUMP_EDITOR_RESULTS,
    JSON.stringify(recorded, null, 2) + '\n');
});

function jobReply(kind) {
  const body = fixture('GET /api/jobs/{job_id}', kind).response.body;
  return JSON.parse(JSON.stringify(body).replaceAll('<uuid:1>', 'results-job')
    .replaceAll('<uuid:2>', 'results-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

test('a partial snapshot settles around the open card, then account reset closes and clears it',
  { timeout: 90_000 }, async t => {
    const playwright = playwrightModule();
    if (!playwright) {
      if (process.env.PEAKCLIP_BROWSER_SMOKE_REQUIRED === '1') throw new Error('Playwright is required');
      t.skip('Playwright не установлен'); return;
    }
    const site = await startSite();
    let browser;
    try {
      browser = await playwright.chromium.launch({ headless: true });
      const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
      let phase = 'running';
      let account = 'first@example.com';
      const owner = fixture('GET /api/auth/me', 'owner').response.body;
      const state = await mockHome(page, site.base, {
        'GET /api/auth/me': () => ({ status: 200, body: { ...owner, email: account } }),
        'POST /api/jobs': { status: 202, body: { job_id: 'results-job' } },
        'GET /api/jobs/results-job': () => ({ status: 200, body: jobReply(phase) }),
      });
      await startRun(page, site.base, state, {
        url: 'https://www.twitch.tv/example/clip/TestClip',
        looks: [['resolution', '720p'], ['vertical', 'off']],
      });
      await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').waitFor({ timeout: 15_000 });
      await page.locator('#clipDeck .cliptile[data-server-key="uid-c1"]').click();
      await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
      const before = await page.evaluate(() => ({
        open: document.querySelector('#clipStage')?.open,
        count: document.querySelector('#clipStageCount')?.textContent,
        selected: document.querySelector('#clipsList .clip:not([hidden])')?.dataset.serverKey,
        cards: document.querySelectorAll('#clipsList .clip').length,
      }));
      assert.deepEqual(before, { open: true, count: '1 из 1', selected: 'uid-c1', cards: 1 });

      phase = 'done';
      await page.waitForFunction(() => document.querySelector('#status-section .stage-pct')?.textContent === '100%'
        && document.querySelectorAll('#clipsList .clip').length === 3, null, { timeout: 15_000 });
      await page.waitForFunction(() => document.querySelector('#clipStageCount')?.textContent === '1 из 3');
      const settled = await page.evaluate(() => ({
        open: document.querySelector('#clipStage')?.open,
        count: document.querySelector('#clipStageCount')?.textContent,
        selected: document.querySelector('#clipsList .clip:not([hidden])')?.dataset.serverKey,
        cards: document.querySelectorAll('#clipsList .clip').length,
      }));
      assert.deepEqual(settled, { open: true, count: '1 из 3', selected: 'uid-c1', cards: 3 });

      account = 'second@example.com';
      await page.evaluate(async () => { await (await import('/src/useAccount.js')).refreshAccount(); });
      await page.waitForFunction(() => !document.querySelector('#clipStage')?.open
        && !document.querySelector('#clipsList .clip')
        && !document.querySelector('#clipDeck .cliptile'), null, { timeout: 15_000 });
      const reset = await page.evaluate(() => ({
        open: document.querySelector('#clipStage')?.open,
        cards: document.querySelectorAll('#clipsList .clip').length,
        tiles: document.querySelectorAll('#clipDeck .cliptile').length,
      }));
      assert.deepEqual(reset, { open: false, cards: 0, tiles: 0 });
      recorded.result = { before, settled, reset };
      assert.deepEqual(state.errors, []);
      assert.deepEqual(state.unexpected, []);
    } finally {
      await closeBrowserSite(browser, site);
    }
  });
