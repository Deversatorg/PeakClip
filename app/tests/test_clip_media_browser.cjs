// Baseline for stage 5.6.6. Record the old player behavior before moving its
// ownership into ClipCardShell; DUMP_CLIP_MEDIA writes the same snapshot thrice.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, closeBrowserSite, fixture, mockHome, startRun } = require('../../frontend/tools/browser/harness.cjs');

const VIDEO = fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4'));
const LOOKS = [['resolution', '720p'], ['vertical', 'off']];

function finishedRun() {
  return JSON.parse(JSON.stringify(fixture('GET /api/jobs/{job_id}', 'done').response.body)
    .replaceAll('<uuid:1>', 'media-job').replaceAll('<uuid:2>', 'media-run')
    .replaceAll('<ts>', '2026-10-21T19:00:00Z'));
}

test('player keeps its video and updates source, links and baked grade after burn', { timeout: 120_000 }, async t => {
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
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'media-job' } },
      'GET /api/jobs/media-job': { status: 200, body: finishedRun() },
      'POST /api/clips/rerender-title': { status: 200, body: {
        url: '/files/media-job/reburned-wide.mp4',
        vertical_url: '/files/media-job/reburned-vertical.mp4',
        files: { vertical: 'media-file-v2' },
        color_grade: { brightness: 0.3, contrast: 1, saturation: 1, gamma: 1 },
      } },
    });
    await page.route('**/files/**', route => route.fulfill({ status: 200, contentType: 'video/mp4', body: VIDEO }));
    await startRun(page, site.base, state, { url: 'https://www.twitch.tv/example/clip/TestClip', looks: LOOKS });
    await page.waitForFunction(() => document.querySelector('#clipsList .clip .clip__player'), null, { timeout: 15_000 })
      .catch(async error => { throw new Error(`Player did not mount: ${JSON.stringify({
        requests: state.seen.map(item => `${item.method} ${item.path}`), errors: state.errors,
        unexpected: state.unexpected, status: await page.locator('#status-section').textContent(),
      })}`, { cause: error }); });
    const key = await page.locator('#clipsList .clip').first().getAttribute('data-clip-key');
    await page.locator(`#clipDeck .cliptile[data-clip-key="${key}"]`).click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    assert.deepEqual(await page.evaluate(() => ['applyBurnResult', 'applyFramingResult', 'recoverClipUrl',
      'isValidClipUrl', 'isNonEmptyString', 'CLIP_STORE', 'storeClipData', 'switchCardVersion',
      'burnSingleCard', 'updateDynamicI18n'].filter(name => Object.hasOwn(window, name))), []);
    await page.evaluate(key => {
      const card = document.querySelector(`#clipsList .clip[data-clip-key="${key}"]`);
      const player = card.querySelector('.clip__player');
      player.dataset.mediaIdentity = 'same';
    }, key);
    await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').fill('После прожига');
    await page.locator('#clipStage .clip:not([hidden]) .clip__title-input').press('Control+Enter');
    await page.waitForFunction(key => {
      const card = document.querySelector(`#clipsList .clip[data-clip-key="${key}"]`);
      return card?.querySelector('.clip__player')?.dataset.bakedGrade?.includes('0.3')
        && card?.querySelector('.clip__title-input')?.value === 'После прожига'
        && card?.querySelector('.clip__download')?.getAttribute('href') === '/files/media-job/reburned-vertical.mp4';
    }, key, { timeout: 10_000 });
    const snapshot = await page.evaluate(key => {
      const card = document.querySelector(`#clipsList .clip[data-clip-key="${key}"]`);
      const next = card.querySelector('.clip__player');
      return {
        sameVideo: next.dataset.mediaIdentity === 'same',
        src: new URL(next.src).pathname,
        fileId: next.dataset.fileId,
        grade: JSON.parse(next.dataset.bakedGrade).brightness,
        wide: card.querySelector('.clip__title-input')?.dataset.url,
        vertical: card.querySelector('.clip__title-input')?.dataset.vurl,
        title: card.querySelector('.clip__title-input')?.value,
        exportHref: card.querySelector('.clip__download')?.getAttribute('href'),
        verticalCard: card.classList.contains('clip--v'),
        verticalPlayer: next.classList.contains('clip__player--v'),
        verticalFootage: card.querySelector('.clip__footpanel')?.dataset.vertical,
        exportFormat: card.querySelector('.clip__export-mount')?.dataset.fmt,
        wideExtra: card.querySelector('.clip__files a')?.getAttribute('href'),
      };
    }, key);
    if (process.env.DUMP_CLIP_MEDIA) fs.writeFileSync(process.env.DUMP_CLIP_MEDIA, JSON.stringify(snapshot, null, 2));
    else assert.deepEqual(snapshot, {
      sameVideo: true, src: '/files/media-job/reburned-vertical.mp4', fileId: 'media-file-v2', grade: 0.3,
      wide: '/files/media-job/reburned-wide.mp4', vertical: '/files/media-job/reburned-vertical.mp4',
      title: 'После прожига', exportHref: '/files/media-job/reburned-vertical.mp4',
      verticalCard: true, verticalPlayer: true, verticalFootage: '1', exportFormat: '9:16',
      wideExtra: '/files/media-job/reburned-wide.mp4',
    });
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await closeBrowserSite(browser, site);
  }
});
