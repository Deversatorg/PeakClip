// Browser regression for the legacy clip-stage dialog and its player cleanup.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { playwrightModule, startSite, fixture, mockHome, homeReady } = require('../../frontend/tools/browser/harness.cjs');

test('legacy clip editor opens, wraps through clips, pauses on close, and reopens', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-job')
      .replaceAll('<uuid:2>', 'clip-editor-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-job' } },
      'GET /api/jobs/clip-editor-job': { status: 200, body: reply },
    });
    // Keep the browser media element real and playable while all app APIs stay mocked.
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    try {
      await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    } catch (error) {
      throw new Error(`Finished run did not render: ${JSON.stringify({ seen: state.seen, errors: state.errors,
        unexpected: state.unexpected, startError: await page.locator('#startError').textContent().catch(() => null),
        status: await page.locator('#status-section').textContent().catch(() => null) })}`, { cause: error });
    }
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    const tiles = page.locator('#clipDeck .cliptile');
    assert.ok(await tiles.count() >= 2);
    await tiles.first().click();
    const dialog = page.locator('#clipStage');
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const count = page.locator('#clipStageCount');
    assert.match(await count.textContent(), /1\s*(из|of)\s*3/);

    await page.locator('#clipStagePrev').click();
    assert.match(await count.textContent(), /3\s*(из|of)\s*3/);
    await page.locator('#clipStageNext').click();
    assert.match(await count.textContent(), /1\s*(из|of)\s*3/);
    await page.locator('#clipStageNext').click();
    assert.match(await count.textContent(), /2\s*(из|of)\s*3/);

    const play = async () => {
      await page.locator('#clipStage .clip:not([hidden]) .clip__player').evaluate(video => video.play());
      await page.waitForFunction(() => {
        const video = document.querySelector('#clipStage .clip:not([hidden]) .clip__player');
        return video && !video.paused;
      });
    };
    const assertPaused = async clipKey => page.waitForFunction(key => {
      const video = document.querySelector(`#clipStage .clip[data-clip-key="${key}"] .clip__player`);
      return video && video.paused;
    }, clipKey);
    await play();
    const switchedClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.locator('#clipStageNext').click();
    await assertPaused(switchedClipKey);
    await play();
    const escapeClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await assertPaused(escapeClipKey);

    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    await play();
    const closeClipKey = await page.locator('#clipStage .clip:not([hidden]) .clip__player')
      .evaluate(video => video.closest('.clip').dataset.clipKey);
    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await assertPaused(closeClipKey);
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('legacy clip editor subtitle panel updates once and retains its preference', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-subs-job')
      .replaceAll('<uuid:2>', 'clip-editor-subs-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    reply.clips[0].words = true;
    reply.clips[0].subtitle_lines = 4;
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-subs-job' } },
      'GET /api/jobs/clip-editor-subs-job': { status: 200, body: reply },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    const tiles = page.locator('#clipDeck .cliptile');
    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    const subsTab = card.locator('.clip__tab[data-tab="subs"]');
    await subsTab.click();
    const toggle = card.locator('.clip__subs-on');
    await toggle.waitFor();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
    // A single click must produce exactly one state transition (one delegated React handler).
    await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'false');
    await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');

    const style = card.locator('.clip__subs-style[data-sub-style="marker_box"]');
    await style.click();
    assert.equal(await style.getAttribute('aria-pressed'), 'true');
    const position = card.locator('.clip__subs-pos[data-sub-pos="middle"]');
    await position.click();
    assert.equal(await position.getAttribute('aria-pressed'), 'true');
    assert.match(await subsTab.locator('.clip__tab-val').textContent(), /плашка|центру/i);

    const preferenceKey = await card.evaluate(el => `peakclip:subs:${el.dataset.runId}:${el.dataset.candidate}`);
    const saved = await page.evaluate(key => JSON.parse(localStorage.getItem(key)), preferenceKey);
    assert.deepEqual(saved, { enabled: true, style: 'marker_box', position: 'middle' });

    await page.locator('#clipStageClose').click();
    await page.waitForFunction(() => !document.querySelector('#clipStage')?.open);
    await tiles.first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const reopened = page.locator('#clipStage .clip:not([hidden])');
    await reopened.locator('.clip__tab[data-tab="subs"]').click();
    assert.equal(await reopened.locator('.clip__subs-on').getAttribute('aria-pressed'), 'true');
    assert.equal(await reopened.locator('.clip__subs-style[data-sub-style="marker_box"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await reopened.locator('.clip__subs-pos[data-sub-pos="middle"]').getAttribute('aria-pressed'), 'true');
    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await reopened.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.deepEqual(burnPayload.subtitles, { enabled: true, style: 'marker_box', position: 'middle' });
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});

test('switching clip versions restores baked subtitle controls and keeps live edits in the burn payload', { timeout: 60_000 }, async t => {
  const playwright = playwrightModule();
  if (!playwright) { t.skip('Playwright не установлен'); return; }
  const site = await startSite();
  let browser;
  try {
    browser = await playwright.chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 }, serviceWorkers: 'block' });
    const done = fixture('GET /api/jobs/{job_id}', 'done').response.body;
    const reply = JSON.parse(JSON.stringify(done).replaceAll('<uuid:1>', 'clip-editor-version-job')
      .replaceAll('<uuid:2>', 'clip-editor-version-run').replaceAll('<ts>', '2026-10-21T19:00:00Z'));
    const versions = [
      { id: 'v1', version_id: 'v1', n: 1, kind: 'original', active: true,
        title: 'Клип c1', title_off: false, subtitles: null },
      { id: 'v2', version_id: 'v2', n: 2, kind: 'burn', active: false,
        title: 'Клип c1', title_off: false,
        subtitles: { style: 'neon_drop', position: 'top' } },
    ];
    reply.clips[0].words = true;
    reply.clips[0].subtitle_lines = 4;
    reply.clips[0].versions = versions;
    reply.clips[0].active_version = 'v1';
    const state = await mockHome(page, site.base, {
      'POST /api/jobs': { status: 202, body: { job_id: 'clip-editor-version-job' } },
      'GET /api/jobs/clip-editor-version-job': { status: 200, body: reply },
      'GET /api/clips/subtitles': { status: 200, body: { subtitles: [] } },
      'POST /api/clips/switch-version': { status: 200, body: {
        // Synthetic API response: models the public clip_versions.response payload.
        ok: true, version_id: 'v2', active_version: 'v2', versions: versions.map(version => ({
          ...version, active: version.version_id === 'v2',
        })),
        title: 'Клип c1', title_style: null, color_grade: null, restored: false,
        music: null, footage: null,
        url: '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.mp4',
        vertical_url: null, subtitle_url: '/files/clip-editor-version-job/clip_1_0-01-00_Клип c1.ass',
      } },
      'POST /api/clips/rerender-title': { status: 400, body: { detail: 'test refusal' } },
    });
    await page.route('**/files/**', route => route.fulfill({
      status: 200, contentType: 'video/mp4',
      body: fs.readFileSync(path.join(__dirname, '../../frontend/public/demo/hero-twitch.mp4')),
    }));
    await page.goto(site.base, { waitUntil: 'domcontentloaded' });
    await homeReady(page, state);
    await page.locator('input[name="platform"][value="twitch"]').check({ force: true });
    await page.locator('input[name="mode"][value="clip"]').check({ force: true });
    await page.locator('#url').fill('https://www.twitch.tv/example/clip/TestClip');
    for (const [name, value] of [['resolution', '720p'], ['vertical', 'off']]) {
      await page.locator('label').filter({ has: page.locator(`input[name="${name}"][value="${value}"]`) }).click();
    }
    await page.waitForFunction(() => !document.querySelector('#startBtn')?.disabled);
    await page.locator('#startBtn').click();
    await page.waitForFunction(() => document.querySelector('#stagePct')?.textContent === '100%', null, { timeout: 10_000 });
    await page.waitForFunction(() => document.querySelectorAll('#clipDeck .cliptile').length >= 2);

    await page.locator('#clipDeck .cliptile').first().click();
    await page.waitForFunction(() => document.querySelector('#clipStage')?.open);
    const card = page.locator('#clipStage .clip:not([hidden])');
    await card.locator('.clip__tab[data-tab="subs"]').click();
    const style = card.locator('.clip__subs-style[data-sub-style="neon_drop"]');
    const position = card.locator('.clip__subs-pos[data-sub-pos="top"]');
    await card.locator('.clip__ver[data-version-id="v2"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden]) .clip__ver.is-active')
      ?.dataset.versionId === 'v2');
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.classList.contains('is-baked'));
    assert.equal(await style.getAttribute('aria-pressed'), 'true', 'active version style is restored in React controls');
    assert.equal(await position.getAttribute('aria-pressed'), 'true', 'active version position is restored in React controls');
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')),
      false, 'controls matching the active file do not ask for a redundant burn');

    await card.locator('.clip__subs-pos[data-sub-pos="middle"]').click();
    await page.waitForFunction(() => document.querySelector('#clipStage .clip:not([hidden])')?.classList.contains('is-live'));
    assert.equal(await card.locator('.clip__download').evaluate(button => button.classList.contains('is-burn')),
      true, 'a changed live subtitle choice marks the file as needing a burn');

    const burnRequest = page.waitForRequest(request => request.method() === 'POST' &&
      request.url().includes('/api/clips/rerender-title'));
    await card.locator('.clip__title-input').press('Control+Enter');
    const burnPayload = (await burnRequest).postDataJSON();
    assert.deepEqual(burnPayload.subtitles, { enabled: true, style: 'neon_drop', position: 'middle' });
    assert.deepEqual(state.errors, []);
    assert.deepEqual(state.unexpected, []);
  } finally {
    await browser?.close();
    await site.close();
  }
});
